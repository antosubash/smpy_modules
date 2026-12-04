/** Admin search index console page (`/admin/search-index/`). */

import { Head, usePage } from '@inertiajs/react';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { AdminResultCard } from '../ui/components/AdminResultCard';
import { AdminSearchToolbar } from '../ui/components/AdminSearchToolbar';
import { IndexStatusPanel } from '../ui/components/IndexStatusPanel';
import { searchAdmin } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type {
  SearchResponse,
  SearchSourceInfo,
  SearchStatusFilter,
  SourceFacet,
} from '../ui/utils/types';

export interface AdminIndexProps {
  initialQuery?: string;
  canManage?: boolean;
  semanticEnabled?: boolean;
  indexingPaused?: boolean;
  sources?: SearchSourceInfo[];
}

const PAGE_SIZE = 20;
const DEBOUNCE_MS = 200;

function syncQueryUrl(query: string): void {
  if (typeof window === 'undefined') return;
  const url = new URL(window.location.href);
  if (query.trim()) url.searchParams.set('q', query.trim());
  else url.searchParams.delete('q');
  window.history.replaceState(window.history.state, '', url.toString());
}

function AdminIndex({
  initialQuery = '',
  canManage = false,
  semanticEnabled = false,
  indexingPaused = false,
  sources = [],
}: AdminIndexProps) {
  const { t } = useT();
  const copy = keys.search.admin;
  const pageProps = usePage().props as { csrfToken?: string };

  const [query, setQuery] = useState(initialQuery);
  const [debouncedQuery, setDebouncedQuery] = useState(initialQuery);
  const [selectedSource, setSelectedSource] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<SearchStatusFilter>('');
  const [localeFilter, setLocaleFilter] = useState<string>('');
  const [offset, setOffset] = useState(0);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const searchControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(query);
      setOffset(0);
      syncQueryUrl(query);
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable) {
        return;
      }
      event.preventDefault();
      inputRef.current?.focus();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const runSearch = useCallback(
    async (signal: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await searchAdmin(
          {
            q: debouncedQuery.trim() || undefined,
            source: selectedSource ? [selectedSource] : undefined,
            status: statusFilter || undefined,
            locale: localeFilter.trim() || undefined,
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
    [copy.error_loading, debouncedQuery, localeFilter, offset, selectedSource, statusFilter, t],
  );

  const triggerSearch = useCallback(() => {
    searchControllerRef.current?.abort();
    const controller = new AbortController();
    searchControllerRef.current = controller;
    void runSearch(controller.signal);
  }, [runSearch]);

  useEffect(() => {
    triggerSearch();
    return () => searchControllerRef.current?.abort();
  }, [triggerSearch]);

  const sourceLabelMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of sources) map.set(s.id, s.label);
    for (const f of response?.facets ?? []) map.set(f.source_id, f.label);
    return map;
  }, [response?.facets, sources]);

  const facetList: SourceFacet[] = useMemo(() => {
    if (response && response.facets.length > 0) return response.facets;
    return sources.map((s) => ({
      source_id: s.id,
      label: s.label,
      label_key: s.label_key,
      count: 0,
    }));
  }, [response, sources]);

  const totalFacetCount = useMemo(
    () => facetList.reduce((acc, f) => acc + f.count, 0),
    [facetList],
  );

  const totalPages = response ? Math.max(1, Math.ceil(response.total / PAGE_SIZE)) : 1;
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  return (
    <>
      <Head title={t(keys.search.page.admin_title)} />
      <div className="mx-auto max-w-5xl space-y-6 px-4 py-6 sm:px-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">{t(copy.title)}</h1>
            <p className="mt-1 text-sm text-muted-foreground">{t(copy.subtitle)}</p>
          </div>
          {response && (
            <span
              className="rounded-full border bg-muted px-2.5 py-1 text-xs font-medium text-muted-foreground"
              data-testid="search-mode-badge"
            >
              {response.mode === 'hybrid' ? t(copy.mode_hybrid) : t(copy.mode_keyword)}
            </span>
          )}
        </header>

        {canManage && (
          <IndexStatusPanel
            csrfToken={pageProps.csrfToken}
            initialPaused={indexingPaused}
            initialSemanticEnabled={semanticEnabled}
            onStatusRefresh={triggerSearch}
          />
        )}

        <AdminSearchToolbar
          inputRef={inputRef}
          query={query}
          onQueryChange={setQuery}
          facets={facetList}
          totalFacetCount={totalFacetCount}
          selectedSource={selectedSource}
          onSelectSource={(sourceId) => {
            setSelectedSource(sourceId);
            setOffset(0);
          }}
          statusFilter={statusFilter}
          onStatusChange={(nextStatus) => {
            setStatusFilter(nextStatus);
            setOffset(0);
          }}
          localeFilter={localeFilter}
          onLocaleChange={(nextLocale) => {
            setLocaleFilter(nextLocale);
            setOffset(0);
          }}
        />

        {error && (
          <div className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
            {error}
          </div>
        )}

        {loading && <p className="text-sm text-muted-foreground">{t(copy.loading)}</p>}

        {!loading && response && (
          <div className="space-y-3">
            <div className="text-xs text-muted-foreground">
              {t(copy.results_count, { count: response.total })}
            </div>

            {response.hits.length === 0 ? (
              <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
                {debouncedQuery.trim() ? t(copy.no_results) : t(copy.empty_prompt)}
              </div>
            ) : (
              <div className="space-y-2.5">
                {response.hits.map((hit) => (
                  <AdminResultCard
                    key={`${hit.source_id}:${hit.doc_id}:${hit.locale}`}
                    hit={hit}
                    sourceLabel={sourceLabelMap.get(hit.source_id) ?? hit.source_id}
                  />
                ))}
              </div>
            )}

            {totalPages > 1 && (
              <div className="flex items-center justify-between pt-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                >
                  {t(copy.prev_page)}
                </Button>
                <span className="text-xs text-muted-foreground">
                  {t(copy.page_indicator, { page: currentPage, pages: totalPages })}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={offset + PAGE_SIZE >= response.total}
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                >
                  {t(copy.next_page)}
                </Button>
              </div>
            )}
          </div>
        )}
      </div>
    </>
  );
}

AdminIndex.layout = [AuthenticatedLayout];
export default AdminIndex;

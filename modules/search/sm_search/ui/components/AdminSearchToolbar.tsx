/** Search input, source facet tabs, and status/locale filter bar for the admin search page. */

import { Search, X } from 'lucide-react';
import type React from 'react';

import { keys, useT } from '../utils/i18n';
import type { SearchStatusFilter, SourceFacet } from '../utils/types';

export interface AdminSearchToolbarProps {
  inputRef: React.RefObject<HTMLInputElement | null>;
  query: string;
  onQueryChange: (value: string) => void;
  facets: SourceFacet[];
  totalFacetCount: number;
  selectedSource: string;
  onSelectSource: (sourceId: string) => void;
  statusFilter: SearchStatusFilter;
  onStatusChange: (status: SearchStatusFilter) => void;
  localeFilter: string;
  onLocaleChange: (locale: string) => void;
}

export function AdminSearchToolbar({
  inputRef,
  query,
  onQueryChange,
  facets,
  totalFacetCount,
  selectedSource,
  onSelectSource,
  statusFilter,
  onStatusChange,
  localeFilter,
  onLocaleChange,
}: AdminSearchToolbarProps) {
  const { t } = useT();
  const copy = keys.search.admin;

  return (
    <div className="space-y-3">
      <div className="relative flex items-center">
        <Search className="pointer-events-none absolute left-3 h-4 w-4 text-muted-foreground" />
        <input
          ref={inputRef}
          type="search"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder={t(copy.search_placeholder)}
          aria-label={t(copy.search_placeholder)}
          className="h-10 w-full rounded-md border bg-background pl-9 pr-20 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
          data-testid="admin-search-input"
        />
        {query ? (
          <button
            type="button"
            onClick={() => onQueryChange('')}
            aria-label={t(copy.clear)}
            className="absolute right-3 rounded p-1 text-muted-foreground hover:text-foreground"
          >
            <X className="h-4 w-4" />
          </button>
        ) : (
          <kbd className="pointer-events-none absolute right-3 hidden rounded border bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground sm:inline">
            /
          </kbd>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={selectedSource === ''}
            onClick={() => onSelectSource('')}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              selectedSource === ''
                ? 'bg-primary text-primary-foreground'
                : 'bg-muted text-muted-foreground hover:text-foreground'
            }`}
          >
            {t(copy.all_sources)} ({totalFacetCount})
          </button>
          {facets.map((facet) => (
            <button
              key={facet.source_id}
              type="button"
              role="tab"
              aria-selected={selectedSource === facet.source_id}
              onClick={() => onSelectSource(facet.source_id)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                selectedSource === facet.source_id
                  ? 'bg-primary text-primary-foreground'
                  : 'bg-muted text-muted-foreground hover:text-foreground'
              }`}
            >
              {facet.label} ({facet.count})
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label={t(copy.status_label)}
            value={statusFilter}
            onChange={(e) => onStatusChange(e.target.value as SearchStatusFilter)}
            className="h-8 rounded-md border bg-background px-2 text-xs"
          >
            <option value="">{t(copy.status_all)}</option>
            <option value="published">{t(copy.status_published)}</option>
            <option value="draft">{t(copy.status_draft)}</option>
          </select>

          <input
            type="text"
            aria-label={t(copy.locale_label)}
            value={localeFilter}
            onChange={(e) => onLocaleChange(e.target.value)}
            placeholder={t(copy.locale_all)}
            className="h-8 w-28 rounded-md border bg-background px-2 text-xs"
          />
        </div>
      </div>
    </div>
  );
}

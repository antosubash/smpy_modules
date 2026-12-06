/** Result card for the admin search index screen. Renders snippets as safe plain text. */

import { ExternalLink } from 'lucide-react';

import { keys, useT } from '../utils/i18n';
import type { SearchHit } from '../utils/types';

export interface AdminResultCardProps {
  hit: SearchHit;
  sourceLabel: string;
}

function safeResultHref(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return trimmed;
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  return null;
}

export function AdminResultCard({ hit, sourceLabel }: AdminResultCardProps) {
  const { t } = useT();
  const copy = keys.search.admin;
  const href = safeResultHref(hit.admin_url) ?? safeResultHref(hit.url);

  return (
    <article
      className="rounded-lg border bg-card p-4 text-card-foreground transition-colors hover:border-foreground/25"
      data-testid="admin-search-hit"
      data-source={hit.source_id}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          {href ? (
            <a
              href={href}
              className="inline-flex items-center gap-1.5 text-base font-semibold text-foreground hover:underline"
            >
              <span>{hit.title}</span>
              <ExternalLink className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            </a>
          ) : (
            <h2 className="text-base font-semibold text-foreground">{hit.title}</h2>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="rounded-md bg-secondary px-2 py-0.5 font-medium text-secondary-foreground">
            {sourceLabel}
          </span>
          <span
            className={`rounded-md px-2 py-0.5 font-medium ${
              hit.is_published
                ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200'
                : 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200'
            }`}
          >
            {hit.is_published ? t(copy.published) : t(copy.draft)}
          </span>
          {hit.locale && (
            <span className="rounded-md border px-1.5 py-0.5 uppercase text-muted-foreground">
              {hit.locale}
            </span>
          )}
        </div>
      </div>

      {hit.snippet && (
        <p className="mt-2 line-clamp-3 text-sm text-muted-foreground">{hit.snippet}</p>
      )}
    </article>
  );
}

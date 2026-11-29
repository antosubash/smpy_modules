import { keys, useT } from '../../utils/i18n';
import type { ExternalMediaUsage, MediaUsage } from '../../utils/mediaApi';

interface Props {
  usages: MediaUsage[];
  total: number;
  externalUsages?: ExternalMediaUsage[];
  externalTotal?: number;
}

/** Which pages and sibling-module items depend on this asset.
 *
 * Named rather than counted, because "used in 3 places" is not actionable and
 * the reason anyone reads this list is to go and detach it from one of them.
 */
export function MediaUsageList({ usages, total, externalUsages = [], externalTotal = 0 }: Props) {
  const { t } = useT();
  const combinedTotal = total + externalTotal;
  const shownCount = usages.length + externalUsages.length;

  const kindLabel = (kind: string): string => {
    if (kind === 'news_article') return t(keys.pagebuilder.usage.kind_news_article);
    return kind;
  };

  if (combinedTotal === 0) {
    return (
      <p
        data-testid="media-usage"
        data-total="0"
        className="rounded-md border border-dashed p-3 text-sm text-muted-foreground"
      >
        {t(keys.pagebuilder.usage.unused)}
      </p>
    );
  }

  return (
    <section
      data-testid="media-usage"
      data-total={combinedTotal}
      aria-label={t(keys.pagebuilder.usage.aria)}
    >
      <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {t(keys.pagebuilder.usage.used_in, { count: combinedTotal })}
      </h2>
      {shownCount > 0 && (
        <ul className="space-y-2">
          {usages.map((usage) => (
            <li key={`page-${usage.page_id}`}>
              <a
                href={`/pagebuilder/${usage.page_id}/edit`}
                className="flex items-baseline justify-between gap-3 rounded-lg border bg-card p-3 transition hover:bg-muted"
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium">{usage.title}</span>
                  <span className="block truncate text-sm text-muted-foreground">
                    /p/{usage.slug}
                  </span>
                </span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {/* Worth distinguishing: a reference only the draft carries is a
                      weaker claim on the asset than one that is live. */}
                  {usage.draft_only ? t(keys.pagebuilder.usage.draft_only) : usage.status}
                </span>
              </a>
            </li>
          ))}
          {externalUsages.map((ref) => (
            <li key={`ext-${ref.kind}-${ref.id}`}>
              <a
                href={ref.url}
                className="flex items-baseline justify-between gap-3 rounded-lg border bg-card p-3 transition hover:bg-muted"
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium">{ref.title}</span>
                  <span className="block truncate text-sm text-muted-foreground">
                    {kindLabel(ref.kind)}
                  </span>
                </span>
                {ref.draft_only && (
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {t(keys.pagebuilder.usage.draft_only)}
                  </span>
                )}
              </a>
            </li>
          ))}
        </ul>
      )}
      {combinedTotal > shownCount && (
        <p className="mt-2 text-sm text-muted-foreground">
          {t(keys.pagebuilder.usage.and_more, { count: combinedTotal - shownCount })}
        </p>
      )}
    </section>
  );
}

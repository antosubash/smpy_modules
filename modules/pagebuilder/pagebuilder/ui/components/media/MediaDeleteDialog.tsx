import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@simple-module-py/ui/components/ui/alert-dialog';
import { type ReactNode, useState } from 'react';

import { keys, useT } from '../../utils/i18n';
import type { MediaInUseConflict } from '../../utils/mediaApi';
import { HttpError } from '../../utils/request';

interface Props {
  assetName: string;
  trigger: ReactNode;
  onDelete: (options?: { force?: boolean }) => Promise<unknown>;
}

function asMediaInUseConflict(error: unknown): MediaInUseConflict | null {
  if (!(error instanceof HttpError) || error.status !== 409 || error.code !== 'media_in_use') {
    return null;
  }
  const data = error.data as Partial<MediaInUseConflict> | undefined;
  if (!data || (!Array.isArray(data.pages) && !Array.isArray(data.external_references))) {
    return null;
  }
  const pages = Array.isArray(data.pages) ? data.pages : [];
  const external = Array.isArray(data.external_references) ? data.external_references : [];
  return {
    pages,
    pages_total: typeof data.pages_total === 'number' ? data.pages_total : pages.length,
    external_references: external,
    external_references_total:
      typeof data.external_references_total === 'number'
        ? data.external_references_total
        : external.length,
  };
}

/** Delete dialog for Media Library items.
 *
 * Calls the checked delete endpoint first. When the server responds 409 with
 * `code: "media_in_use"`, stays open and lists both PageBuilder pages and
 * sibling-module references (e.g. News articles), offering a force-delete
 * confirmation if the user still wants to remove the file.
 */
export function MediaDeleteDialog({ assetName, trigger, onDelete }: Props) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<MediaInUseConflict | null>(null);

  const kindLabel = (kind: string): string => {
    if (kind === 'news_article') return t(keys.pagebuilder.usage.kind_news_article);
    return kind;
  };

  const handleOpenChange = (next: boolean) => {
    if (pending) return;
    setOpen(next);
    if (!next) {
      setError(null);
      setConflict(null);
    }
  };

  const execute = async (force: boolean) => {
    setPending(true);
    setError(null);
    try {
      await onDelete({ force });
      setOpen(false);
      setConflict(null);
    } catch (e) {
      const inUse = !force ? asMediaInUseConflict(e) : null;
      if (inUse) {
        setConflict(inUse);
      } else {
        setError(
          e instanceof Error
            ? e.message
            : t(keys.pagebuilder.confirm.failed, { action: t(keys.pagebuilder.grid.delete) }),
        );
      }
    } finally {
      setPending(false);
    }
  };

  return (
    <AlertDialog open={open} onOpenChange={handleOpenChange}>
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="[overflow-wrap:anywhere]">
            {t(keys.pagebuilder.grid.delete_title, { name: assetName })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {conflict
              ? t(keys.pagebuilder.usage.in_use_delete_warning)
              : t(keys.pagebuilder.grid.delete_description)}
          </AlertDialogDescription>
        </AlertDialogHeader>

        {conflict && (
          <div className="max-h-60 space-y-2 overflow-y-auto py-1" data-testid="media-in-use-list">
            <ul className="space-y-1.5 text-sm">
              {conflict.pages.map((page) => (
                <li
                  key={`page-${page.page_id}`}
                  className="flex items-baseline justify-between gap-2 rounded border px-2.5 py-1.5"
                >
                  <a
                    href={`/pagebuilder/${page.page_id}/edit`}
                    className="truncate font-medium underline-offset-2 hover:underline"
                  >
                    {page.title}
                  </a>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {t(keys.pagebuilder.usage.kind_page)}
                    {page.draft_only ? ` · ${t(keys.pagebuilder.usage.draft_only)}` : ''}
                  </span>
                </li>
              ))}
              {conflict.external_references.map((ref) => (
                <li
                  key={`ext-${ref.kind}-${ref.id}`}
                  className="flex items-baseline justify-between gap-2 rounded border px-2.5 py-1.5"
                >
                  <a
                    href={ref.url}
                    className="truncate font-medium underline-offset-2 hover:underline"
                  >
                    {ref.title}
                  </a>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {kindLabel(ref.kind)}
                    {ref.draft_only ? ` · ${t(keys.pagebuilder.usage.draft_only)}` : ''}
                  </span>
                </li>
              ))}
            </ul>
            {conflict.pages_total + conflict.external_references_total >
              conflict.pages.length + conflict.external_references.length && (
              <p className="text-xs text-muted-foreground">
                {t(keys.pagebuilder.usage.and_more, {
                  count:
                    conflict.pages_total +
                    conflict.external_references_total -
                    (conflict.pages.length + conflict.external_references.length),
                })}
              </p>
            )}
          </div>
        )}

        {error && <p className="text-sm text-destructive">{error}</p>}

        <AlertDialogFooter>
          <AlertDialogCancel disabled={pending}>
            {t(keys.pagebuilder.confirm.cancel)}
          </AlertDialogCancel>
          <AlertDialogAction
            disabled={pending}
            className="bg-destructive text-white hover:bg-destructive/90"
            onClick={(e) => {
              e.preventDefault();
              void execute(Boolean(conflict));
            }}
          >
            {pending
              ? t(keys.pagebuilder.confirm.working)
              : conflict
                ? t(keys.pagebuilder.usage.force_delete)
                : t(keys.pagebuilder.grid.delete)}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

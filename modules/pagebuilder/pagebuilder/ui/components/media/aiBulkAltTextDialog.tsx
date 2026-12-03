/**
 * Bulk AI alt-text suggestion trigger + review/accept dialog for the media
 * library.
 *
 * Loaded only through `pagebuilder/ai-extensions.ts`. Runs the background task
 * and presents every suggestion for explicit editor review/editing before
 * saving via `updateAsset`.
 */

import { AiAssistButton, AiQuotaError, useAiStatus } from '@simple-module-py/ai';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@simple-module-py/ui/components/ui/dialog';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { Loader2 } from 'lucide-react';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { toast } from 'sonner';

import { keys, useT } from '../../utils/i18n';
import {
  type BulkAltTextJobRead,
  getBulkSuggestAltText,
  startBulkSuggestAltText,
  updateAsset,
} from '../../utils/mediaApi';
import type { BulkAltTextSuggestProps } from './aiAltTextRegistry';
import {
  BulkAltTextReviewList,
  type EditableAltTextItem,
  toAiErrorInput,
  toEditableItems,
} from './aiBulkAltTextList';

const POLL_INTERVAL_MS = 1500;

export function BulkAltTextSuggest({
  locales,
  defaultLocale,
  folder,
  onApplied,
}: BulkAltTextSuggestProps) {
  const { t } = useT();
  const status = useAiStatus();
  const localeSelectId = useId();
  const [open, setOpen] = useState(false);
  const [locale, setLocale] = useState(defaultLocale);
  const [job, setJob] = useState<BulkAltTextJobRead | null>(null);
  const [items, setItems] = useState<EditableAltTextItem[]>([]);
  const [starting, setStarting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const sessionRef = useRef(0);

  useEffect(() => {
    setLocale(defaultLocale);
  }, [defaultLocale]);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  useEffect(
    () => () => {
      sessionRef.current += 1;
      stopPolling();
    },
    [stopPolling],
  );

  const pollJob = useCallback(async (jobId: string, session: number) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const next = await getBulkSuggestAltText(jobId, controller.signal);
      if (controller.signal.aborted || sessionRef.current !== session) return;
      setJob(next);
      if (next.status === 'queued' || next.status === 'running') {
        pollTimerRef.current = setTimeout(() => void pollJob(jobId, session), POLL_INTERVAL_MS);
      } else {
        setItems(toEditableItems(next.suggestions));
        if (next.error) setError(next.error);
      }
    } catch (err) {
      if (controller.signal.aborted || sessionRef.current !== session) return;
      setError(toAiErrorInput(err));
    }
  }, []);

  if (!status.vision) {
    return null;
  }

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      sessionRef.current += 1;
      stopPolling();
      setJob(null);
      setItems([]);
      setError(null);
      setStarting(false);
      setSaving(false);
    }
    setOpen(next);
  };

  const handleStart = async () => {
    stopPolling();
    const session = ++sessionRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    setStarting(true);
    setError(null);
    setItems([]);
    try {
      const started = await startBulkSuggestAltText(
        { locale, folder: folder === null ? undefined : folder },
        controller.signal,
      );
      if (controller.signal.aborted || sessionRef.current !== session) return;
      setJob(started);
      if (started.status === 'queued' || started.status === 'running') {
        pollTimerRef.current = setTimeout(
          () => void pollJob(started.job_id, session),
          POLL_INTERVAL_MS,
        );
      } else {
        setItems(toEditableItems(started.suggestions));
        if (started.error) setError(started.error);
      }
    } catch (err) {
      if (controller.signal.aborted || sessionRef.current !== session) return;
      setError(toAiErrorInput(err));
    } finally {
      if (sessionRef.current === session) setStarting(false);
    }
  };

  const selectedItems = items.filter((it) => it.selected && it.draft.trim().length > 0);

  const handleApplySelected = async () => {
    if (selectedItems.length === 0) return;
    setSaving(true);
    setError(null);
    let saved = 0;
    try {
      for (const item of selectedItems) {
        await updateAsset(item.asset_id, { alt_text: item.draft.trim() });
        saved += 1;
      }
      toast.success(t(keys.pagebuilder.media_ai.saved_toast, { count: saved }));
      onApplied();
      handleOpenChange(false);
    } catch {
      setError(t(keys.pagebuilder.media_ai.save_failed));
      if (saved > 0) onApplied();
    } finally {
      setSaving(false);
    }
  };

  const isRunning = starting || job?.status === 'queued' || job?.status === 'running';
  const isFinished = job !== null && (job.status === 'succeeded' || job.status === 'failed');

  return (
    <>
      <AiAssistButton
        tier="vision"
        whenUnavailable="hide"
        variant="outline"
        size="default"
        label={t(keys.pagebuilder.media_ai.bulk_button)}
        onClick={() => setOpen(true)}
        data-testid="bulk-suggest-alt-button"
      />

      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{t(keys.pagebuilder.media_ai.bulk_title)}</DialogTitle>
            <DialogDescription>{t(keys.pagebuilder.media_ai.bulk_description)}</DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            {error !== null && error !== undefined && error !== '' && (
              <AiQuotaError error={error} />
            )}

            {!job && locales.length > 1 && (
              <div className="grid gap-1.5">
                <Label htmlFor={localeSelectId}>{t(keys.pagebuilder.media_ai.language)}</Label>
                <select
                  id={localeSelectId}
                  value={locale}
                  disabled={isRunning}
                  onChange={(e) => setLocale(e.target.value)}
                  className="h-9 rounded-md border bg-background px-3 text-sm"
                  data-testid="bulk-suggest-locale"
                >
                  {locales.map((loc) => (
                    <option key={loc} value={loc}>
                      {loc}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {isRunning && (
              <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                <span>
                  {t(keys.pagebuilder.media_ai.progress, {
                    processed: job?.processed ?? 0,
                    total: job?.total ?? 0,
                  })}
                </span>
              </div>
            )}

            {isFinished && items.length === 0 && !error && (
              <p className="py-4 text-sm text-muted-foreground">
                {t(keys.pagebuilder.media_ai.empty)}
              </p>
            )}

            {isFinished && items.length > 0 && (
              <BulkAltTextReviewList
                items={items}
                disabled={saving}
                onToggle={(assetId, selected) =>
                  setItems((prev) =>
                    prev.map((row) => (row.asset_id === assetId ? { ...row, selected } : row)),
                  )
                }
                onChangeDraft={(assetId, draft) =>
                  setItems((prev) =>
                    prev.map((row) => (row.asset_id === assetId ? { ...row, draft } : row)),
                  )
                }
              />
            )}
          </div>

          <DialogFooter className="gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={saving}
              onClick={() => handleOpenChange(false)}
            >
              {isFinished && items.length === 0
                ? t(keys.pagebuilder.media_ai.close)
                : t(keys.pagebuilder.media_ai.cancel)}
            </Button>

            {!job && (
              <Button type="button" disabled={isRunning} onClick={() => void handleStart()}>
                {t(keys.pagebuilder.media_ai.start)}
              </Button>
            )}

            {isFinished && items.length > 0 && (
              <Button
                type="button"
                disabled={saving || selectedItems.length === 0}
                onClick={() => void handleApplySelected()}
                data-testid="bulk-apply-selected"
              >
                {saving
                  ? t(keys.pagebuilder.media_ai.applying)
                  : t(keys.pagebuilder.media_ai.apply_selected, { count: selectedItems.length })}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

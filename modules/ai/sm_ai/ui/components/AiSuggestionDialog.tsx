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
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { Loader2, RefreshCw } from 'lucide-react';
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';

import { keys, useT } from '../utils/i18n';
import { AiQuotaError } from './AiQuotaError';

export type AiSuggestionDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Suggested text returned by the AI; editable before accepting. */
  suggestion: string;
  /** Called with the (possibly edited) text when the user clicks Accept. */
  onAccept: (value: string) => void;
  /** Optional callback when the user clicks Discard or closes the dialog. */
  onDiscard?: () => void;
  /** Optional callback to re-run generation; renders a Regenerate button. */
  onRegenerate?: () => void;
  /** True while the AI request is in flight. */
  loading?: boolean;
  /** Error from the AI call (rendered inline via `AiQuotaError`). */
  error?: unknown;
  title?: string;
  description?: string;
  fieldLabel?: string;
  acceptLabel?: string;
  discardLabel?: string;
  regenerateLabel?: string;
  rows?: number;
  className?: string;
};

/**
 * Reusable modal for reviewing, editing, and accepting or discarding an AI
 * text suggestion, with built-in loading, regenerate, and `AiQuotaError` states.
 */
export function AiSuggestionDialog({
  open,
  onOpenChange,
  suggestion,
  onAccept,
  onDiscard,
  onRegenerate,
  loading = false,
  error,
  title,
  description,
  fieldLabel,
  acceptLabel,
  discardLabel,
  regenerateLabel,
  rows = 6,
  className,
}: AiSuggestionDialogProps) {
  const { t } = useT();
  const s = keys.ai.suggestion;
  const fieldId = useId();
  const [draft, setDraft] = useState(suggestion);
  const openerRef = useRef<HTMLElement | null>(null);
  const prevLoadingRef = useRef(loading);
  const hasError = error !== null && error !== undefined && error !== '';

  const restoreOpenerFocus = () => {
    const target = openerRef.current;
    openerRef.current = null;
    if (target?.isConnected) {
      target.focus();
    }
  };

  useLayoutEffect(() => {
    if (open) {
      const active = document.activeElement;
      if (active instanceof HTMLElement && active !== document.body) {
        openerRef.current = active;
      }
      return;
    }
    if (openerRef.current) {
      queueMicrotask(() => {
        const target = openerRef.current;
        openerRef.current = null;
        if (target?.isConnected) {
          target.focus();
        }
      });
    }
  }, [open]);

  useEffect(() => {
    if (open) setDraft(suggestion);
  }, [suggestion, open]);

  useEffect(() => {
    if (open && prevLoadingRef.current && !loading && !hasError) {
      setDraft(suggestion);
    }
    prevLoadingRef.current = loading;
  }, [open, loading, hasError, suggestion]);

  const handleCloseAutoFocus = (event: Event) => {
    if (openerRef.current?.isConnected) {
      event.preventDefault();
      restoreOpenerFocus();
    }
  };

  const handleDiscard = () => {
    onDiscard?.();
    onOpenChange(false);
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onDiscard?.();
        onOpenChange(next);
      }}
    >
      <DialogContent className={className} onCloseAutoFocus={handleCloseAutoFocus}>
        <DialogHeader>
          <DialogTitle>{title ?? t(s.title)}</DialogTitle>
          <DialogDescription>{description ?? t(s.description)}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3" aria-busy={loading || undefined}>
          {hasError && <AiQuotaError error={error} />}

          {loading ? (
            <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              <span>{t(s.loading)}</span>
            </div>
          ) : (
            <div className="space-y-1.5">
              <Label htmlFor={fieldId}>{fieldLabel ?? t(s.field_label)}</Label>
              <Textarea
                id={fieldId}
                rows={rows}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                className="wrap-anywhere"
              />
            </div>
          )}
        </div>

        <DialogFooter className="gap-2 sm:justify-between">
          <div>
            {onRegenerate && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={loading}
                onClick={onRegenerate}
              >
                <RefreshCw className="size-4" aria-hidden="true" />
                <span>{regenerateLabel ?? t(s.regenerate)}</span>
              </Button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" variant="outline" onClick={handleDiscard}>
              {discardLabel ?? t(s.discard)}
            </Button>
            <Button
              type="button"
              disabled={loading || draft.trim().length === 0}
              onClick={() => onAccept(draft)}
            >
              {acceptLabel ?? t(s.accept)}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

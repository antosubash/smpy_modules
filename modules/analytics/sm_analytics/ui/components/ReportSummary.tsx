import { AiAssistButton, AiQuotaError, useAiStatus } from '@simple-module-py/ai';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { RefreshCw, Sparkles, X } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { summariseReport } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import type { Filters, ReportSummaryResult } from '../utils/types';

export type ReportSummaryState = {
  summary: ReportSummaryResult | null;
  error: unknown;
  loading: boolean;
  generate: () => void;
  dismiss: () => void;
  dismissError: () => void;
};

/**
 * Ephemeral plain-language summary state scoped to the currently loaded report.
 * Automatically cancels any in-flight request and clears stale output when the
 * selected property or filters change.
 */
export function useReportSummary(propertyId: string, filters: Filters): ReportSummaryState {
  const { locale } = useT();
  const scope = JSON.stringify([propertyId, filters]);
  const [snapshot, setSnapshot] = useState<{ scope: string; data: ReportSummaryResult } | null>(
    null,
  );
  const [errorState, setErrorState] = useState<{ scope: string; value: unknown } | null>(null);
  const [loadingScope, setLoadingScope] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: abort any in-flight summary request when the report scope changes.
  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
      controllerRef.current = null;
    };
  }, [scope]);

  const generate = useCallback(() => {
    if (!propertyId) return;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoadingScope(scope);
    setErrorState(null);
    summariseReport(propertyId, filters, locale, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setSnapshot({ scope, data: result });
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        if (reason instanceof DOMException && reason.name === 'AbortError') return;
        setErrorState({ scope, value: reason });
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingScope((current) => (current === scope ? null : current));
        }
      });
  }, [propertyId, filters, locale, scope]);

  const dismiss = useCallback(() => {
    controllerRef.current?.abort();
    setSnapshot(null);
    setLoadingScope(null);
  }, []);

  const dismissError = useCallback(() => {
    setErrorState(null);
  }, []);

  return {
    summary: snapshot?.scope === scope ? snapshot.data : null,
    error: errorState?.scope === scope ? errorState.value : null,
    loading: loadingScope === scope,
    generate,
    dismiss,
    dismissError,
  };
}

export function ReportSummaryButton({
  loading,
  disabled,
  onGenerate,
}: {
  loading: boolean;
  disabled: boolean;
  onGenerate: () => void;
}) {
  const { t } = useT();
  return (
    <AiAssistButton
      tier="fast"
      label={t(loading ? keys.analytics.summary.loading : keys.analytics.summary.button)}
      loading={loading}
      disabled={disabled}
      onClick={onGenerate}
      data-testid="analytics-summarise-button"
    />
  );
}

export function ReportSummaryPanel({ state }: { state: ReportSummaryState }) {
  const { t } = useT();
  const aiStatus = useAiStatus();
  if (!aiStatus.fast) return null;
  if (!state.error && !state.summary) return null;

  const periodLabel = state.summary
    ? state.summary.previous_period
      ? t(keys.analytics.summary.compared_to, {
          start: state.summary.period.start,
          end: state.summary.period.end,
          prev_start: state.summary.previous_period.start,
          prev_end: state.summary.previous_period.end,
        })
      : t(keys.analytics.summary.period_only, {
          start: state.summary.period.start,
          end: state.summary.period.end,
        })
    : '';

  return (
    <div className="space-y-3">
      {state.error !== null && state.error !== undefined && (
        <AiQuotaError
          error={state.error}
          onDismiss={state.dismissError}
          data-testid="analytics-summary-error"
        />
      )}
      {state.summary && (
        <section
          aria-label={t(keys.analytics.summary.title)}
          data-testid="analytics-summary-panel"
          className="rounded-lg border bg-card p-4 shadow-xs"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <h2 className="flex items-center gap-1.5 text-sm font-medium">
                <Sparkles className="size-4 text-muted-foreground" aria-hidden="true" />
                <span>{t(keys.analytics.summary.title)}</span>
              </h2>
              <p className="mt-0.5 text-xs text-muted-foreground">{periodLabel}</p>
            </div>
            <div className="flex items-center gap-1">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={state.loading}
                onClick={state.generate}
                data-testid="analytics-summary-regenerate"
              >
                <RefreshCw
                  className={`size-3.5 ${state.loading ? 'animate-spin' : ''}`}
                  aria-hidden="true"
                />
                <span>{t(keys.analytics.summary.regenerate)}</span>
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon-xs"
                onClick={state.dismiss}
                aria-label={t(keys.analytics.summary.dismiss)}
                data-testid="analytics-summary-dismiss"
              >
                <X className="size-3.5" aria-hidden="true" />
              </Button>
            </div>
          </div>
          <p className="mt-3 text-sm leading-relaxed text-foreground">{state.summary.summary}</p>
        </section>
      )}
    </div>
  );
}

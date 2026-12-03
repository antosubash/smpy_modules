import { AiAssistButton, AiQuotaError, useAiStatus } from '@simple-module-py/ai';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { RefreshCw, Sparkles, X } from 'lucide-react';
import { keys, useT } from '../utils/i18n';
import type { ReportSummaryButtonProps, ReportSummaryPanelProps } from './ReportSummary';

export function ReportSummaryAiButton({ loading, disabled, onGenerate }: ReportSummaryButtonProps) {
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

export function ReportSummaryAiPanel({ state }: ReportSummaryPanelProps) {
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

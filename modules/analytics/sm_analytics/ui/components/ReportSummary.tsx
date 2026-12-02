import type { ComponentType } from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { summariseReport } from '../utils/api';
import { useT } from '../utils/i18n';
import type { Filters, ReportSummaryResult } from '../utils/types';

export type ReportSummaryState = {
  summary: ReportSummaryResult | null;
  error: unknown;
  loading: boolean;
  generate: () => void;
  dismiss: () => void;
  dismissError: () => void;
};

export type ReportSummaryButtonProps = {
  loading: boolean;
  disabled: boolean;
  onGenerate: () => void;
};

export type ReportSummaryPanelProps = {
  state: ReportSummaryState;
};

export type ReportSummaryComponents = {
  Button: ComponentType<ReportSummaryButtonProps>;
  Panel: ComponentType<ReportSummaryPanelProps>;
};

let registered: ReportSummaryComponents | null = null;

/** Registered at boot only by the optional `ai-extensions.ts` entry. */
export function registerReportSummary(components: ReportSummaryComponents | null) {
  registered = components;
}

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

  // biome-ignore lint/correctness/useExhaustiveDependencies: abort any in-flight summary request and reset loading when the report scope changes.
  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
      controllerRef.current = null;
      setLoadingScope(null);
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
        if (controllerRef.current === controller) {
          controllerRef.current = null;
        }
        if (!controller.signal.aborted) {
          setLoadingScope((current) => (current === scope ? null : current));
        }
      });
  }, [propertyId, filters, locale, scope]);

  const dismiss = useCallback(() => {
    controllerRef.current?.abort();
    controllerRef.current = null;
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

export function ReportSummaryButton(props: ReportSummaryButtonProps) {
  if (!registered) return null;
  const ButtonComponent = registered.Button;
  return <ButtonComponent {...props} />;
}

export function ReportSummaryPanel(props: ReportSummaryPanelProps) {
  if (!registered) return null;
  const PanelComponent = registered.Panel;
  return <PanelComponent {...props} />;
}

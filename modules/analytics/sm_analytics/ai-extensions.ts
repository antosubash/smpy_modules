/**
 * Registers analytics' optional AI report summary UI when `simple_module_ai`
 * is installed.
 *
 * This file and `ReportSummaryAi.tsx` are the only frontend entries that import
 * `@simple-module-py/ai`. It is globbed eagerly by `sm_ai/puck-blocks.ts`, so a
 * standalone host without `simple_module_ai` never builds it and never needs to
 * resolve `@simple-module-py/ai`.
 */
import { registerReportSummary } from './ui/components/ReportSummary';
import { ReportSummaryAiButton, ReportSummaryAiPanel } from './ui/components/ReportSummaryAi';

registerReportSummary({
  Button: ReportSummaryAiButton,
  Panel: ReportSummaryAiPanel,
});

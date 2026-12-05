/** Translation keys for the closed sets the pages render (status, kind, error code). */

import { keys, type Translate } from './i18n';
import type { RunStatus, StatusFilter, StepKind, StepStatus } from './types';

const copy = keys.workflows;

export const STATUS_LABEL: Record<StatusFilter, string> = {
  pending: copy.status.pending,
  running: copy.status.running,
  sleeping: copy.status.sleeping,
  waiting: copy.status.waiting,
  completed: copy.status.completed,
  failed: copy.status.failed,
  cancelled: copy.status.cancelled,
  stuck: copy.status.stuck,
};

export const STEP_STATUS_LABEL: Record<StepStatus, string> = {
  completed: copy.step_status.completed,
  failed: copy.step_status.failed,
  waiting: copy.step_status.waiting,
};

export const KIND_LABEL: Record<StepKind, string> = {
  step: copy.kind.step,
  sleep: copy.kind.sleep,
  wait: copy.kind.wait,
  token: copy.kind.token,
};

export type KnownErrorCode =
  | 'step_failed'
  | 'replay_mismatch'
  | 'version_mismatch'
  | 'stuck'
  | 'definition_missing'
  | 'cancelled';

export const ERROR_CODE_LABEL: Record<KnownErrorCode, string> = {
  step_failed: copy.error_code.step_failed,
  replay_mismatch: copy.error_code.replay_mismatch,
  version_mismatch: copy.error_code.version_mismatch,
  stuck: copy.error_code.stuck,
  definition_missing: copy.error_code.definition_missing,
  cancelled: copy.error_code.cancelled,
};

export function isKnownErrorCode(code: string): code is KnownErrorCode {
  return Object.hasOwn(ERROR_CODE_LABEL, code);
}

export type Tone = 'neutral' | 'active' | 'good' | 'bad';

export const STATUS_TONE: Record<RunStatus, Tone> = {
  pending: 'neutral',
  running: 'active',
  sleeping: 'active',
  waiting: 'active',
  completed: 'good',
  failed: 'bad',
  cancelled: 'neutral',
};

/** The message for a refused action: 404 and 409 have their own wording. */
export function actionErrorKey(status: number): string {
  if (status === 404) return copy.actions.not_found;
  if (status === 409) return copy.actions.conflict;
  return copy.actions.failed;
}

/** A timestamp in the viewer's locale, or the empty string. */
export function formatTime(value: string | null | undefined): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

/** Who a wait is assigned to, from the viewer's side: their role, them, or anyone allowed. */
export function assignedLabel(
  t: Translate,
  binding: { user: boolean; role: string | null },
): string {
  if (binding.role) return t(copy.waits.bound_role, { role: binding.role });
  return binding.user ? t(copy.approve.assigned_you) : t(copy.waits.bound_anyone);
}

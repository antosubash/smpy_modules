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

/** A `waiting` step of a run that is no longer active will never be answered. */
export const STEP_CLOSED_LABEL = copy.step_status.closed;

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

/** The server caps a resume note at this many characters. */
export const MAX_NOTE_LENGTH = 2000;

/** The message for a refused answer: a 422 is a note over the server's cap. */
export function answerErrorKey(status: number): string {
  return status === 422 ? copy.waits.note_too_long : actionErrorKey(status);
}

/** `locale` as a tag `Intl` accepts: blank or malformed becomes `en`, `_` becomes `-`. */
export function intlLocale(locale: string | null | undefined): string {
  const tag = (locale ?? '').trim().replace(/_/g, '-');
  if (!tag) return 'en';
  try {
    return Intl.getCanonicalLocales(tag)[0] ?? 'en';
  } catch {
    return 'en';
  }
}

/** A timestamp in the console's language, or the empty string. */
export function formatTime(value: string | null | undefined, locale?: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(intlLocale(locale));
}

/** Who a wait is assigned to, from the viewer's side: their role, them, or anyone allowed. */
export function assignedLabel(
  t: Translate,
  binding: { user: boolean; role: string | null },
): string {
  if (binding.role) return t(copy.waits.bound_role, { role: binding.role });
  return binding.user ? t(copy.approve.assigned_you) : t(copy.waits.bound_anyone);
}

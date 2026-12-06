/** Props the `Workflows/Runs`, `Workflows/Run` and `Workflows/Approve` pages receive (`web/`). */

export const RUN_STATUSES = [
  'pending',
  'running',
  'sleeping',
  'waiting',
  'completed',
  'failed',
  'cancelled',
] as const;
export type RunStatus = (typeof RUN_STATUSES)[number];
export type StatusFilter = RunStatus | 'stuck';
/** Every status a list can filter on, in display order. */
export const STATUS_FILTERS: readonly StatusFilter[] = [...RUN_STATUSES, 'stuck'];

export type StepKind = 'step' | 'sleep' | 'wait' | 'token';
export type StepStatus = 'completed' | 'failed' | 'waiting';

export interface RunRow {
  id: string;
  name: string;
  version: number;
  status: RunStatus;
  stuck: boolean;
  attempts: number;
  start_key: string | null;
  initiator_user_id: string | null;
  /** Display name from the user directory; ``null`` when unknown. */
  initiator_name: string | null;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
  wake_at: string | null;
}

export type RunCounts = Record<RunStatus, number> & { stuck: number };

export interface RunsFilters {
  status: StatusFilter | null;
  name: string | null;
}

export interface RunsProps {
  runs: RunRow[];
  counts: RunCounts;
  filters: RunsFilters;
  definitions: string[];
  page: number;
  pages: number;
  total: number;
  can: { manage: boolean; startDemo: boolean };
}

export interface RunError {
  code: string;
  [key: string]: unknown;
}

export interface RunDetail extends RunRow {
  input: unknown;
  output: unknown;
  error: RunError | null;
  correlation_id: string | null;
  heartbeat_at: string | null;
  definition_registered: boolean;
}

export interface StepRow {
  seq: number;
  name: string;
  kind: StepKind;
  status: StepStatus;
  attempts: number;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  output: unknown;
  error: string | null;
}

export interface WaitRow {
  name: string;
  user_id: string | null;
  user_name: string | null;
  role: string | null;
  /** ``null``: the wait has no timeout and its token never expires. */
  expires_at: string | null;
  consumed_at: string | null;
  created_at: string;
  expired: boolean;
}

export interface RunProps {
  run: RunDetail;
  steps: StepRow[];
  waits: WaitRow[];
  can: { manage: boolean; resume: Record<string, boolean> };
}

/** Statuses a run can still move out of: Cancel applies to these. */
export const ACTIVE_STATUSES: ReadonlySet<RunStatus> = new Set([
  'pending',
  'running',
  'sleeping',
  'waiting',
]);

/**
 * `Workflows/Approve` (`web/approve.py`): every unusable link is the same `{ valid: false }`;
 * `ready: false` is an open token whose run is not yet waiting on it (nothing else is sent).
 */
export type ApproveProps =
  | { valid: false }
  | { valid: true; ready: false }
  | {
      valid: true;
      ready: true;
      token: string;
      wait: {
        name: string;
        /** ``null``: no deadline. */
        expires_at: string | null;
        binding: { user: boolean; role: string | null };
      };
      run: {
        id: string;
        name: string;
        version: number;
        created_at: string;
        initiator_user_id: string | null;
        initiator_name: string | null;
        input: unknown;
      };
      can: { view: boolean };
    };

/** One open wait in the inbox (`web/inbox.py`). */
export interface InboxItem {
  run_id: string;
  workflow: string;
  version: number;
  wait: string;
  initiator_user_id: string | null;
  initiator_name: string | null;
  created_at: string | null;
  /** ``null``: no deadline. */
  expires_at: string | null;
  binding: { user: boolean; role: string | null };
}

/** `Workflows/Inbox` (`web/inbox.py`). */
export interface InboxProps {
  items: InboxItem[];
  page: number;
  pages: number;
  total: number;
  can: { view: boolean };
}

/** One registered definition on the definitions page (`web/definitions.py`). */
export interface DefinitionRow {
  name: string;
  version: number;
  previous_versions: number[];
  input_model: string;
  /** Only statuses that have runs. */
  counts: Partial<Record<RunStatus, number>>;
  stuck: number;
  last_failure: { run_id: string; at: string | null; message: string } | null;
}

/** A name with runs but no registered definition. */
export interface OrphanRow {
  name: string;
  counts: Partial<Record<RunStatus, number>>;
  stuck: number;
}

/** `Workflows/Definitions` (`web/definitions.py`). */
export interface DefinitionsProps {
  definitions: DefinitionRow[];
  orphans: OrphanRow[];
}

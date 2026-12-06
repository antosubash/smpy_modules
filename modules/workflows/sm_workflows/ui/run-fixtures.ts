import type { RunProps } from './utils/types';

export const BASE = '/api/workflows/runs/r1';

/** A waiting run with one finished step and one open, answerable wait. */
export function props(
  overrides: Partial<RunProps> = {},
  run: Partial<RunProps['run']> = {},
): RunProps {
  return {
    run: {
      id: 'r1',
      name: 'demo.approval',
      version: 1,
      status: 'waiting',
      stuck: false,
      attempts: 1,
      start_key: null,
      initiator_user_id: 'u-1',
      initiator_name: null,
      created_at: '2026-12-04T10:00:00+00:00',
      updated_at: '2026-12-04T10:05:00+00:00',
      finished_at: null,
      wake_at: null,
      input: { order: 17 },
      output: null,
      error: null,
      correlation_id: null,
      heartbeat_at: null,
      definition_registered: true,
      ...run,
    },
    steps: [
      {
        seq: 0,
        name: 'prepare',
        kind: 'step',
        status: 'completed',
        attempts: 1,
        started_at: '2026-12-04T10:00:00+00:00',
        finished_at: '2026-12-04T10:00:01+00:00',
        duration_ms: 1000,
        output: { prepared: true },
        error: null,
      },
      {
        seq: 1,
        name: 'approval',
        kind: 'wait',
        status: 'waiting',
        attempts: 1,
        started_at: '2026-12-04T10:00:02+00:00',
        finished_at: null,
        duration_ms: null,
        output: null,
        error: null,
      },
    ],
    waits: [
      {
        name: 'approval',
        user_id: null,
        user_name: null,
        role: 'admin',
        expires_at: '2026-12-07T10:00:00+00:00',
        consumed_at: null,
        created_at: '2026-12-04T10:00:02+00:00',
        expired: false,
      },
    ],
    can: { manage: true, resume: { approval: true } },
    ...overrides,
  };
}

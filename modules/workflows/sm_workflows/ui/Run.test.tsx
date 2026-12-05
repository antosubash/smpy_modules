// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RunProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));

const { button, click, flush, mount, router, setValue, stubFetch } = await import(
  './page-test-support'
);
const { default: Run } = await import('../pages/Run');

const BASE = '/api/workflows/runs/r1';

function props(overrides: Partial<RunProps> = {}, run: Partial<RunProps['run']> = {}): RunProps {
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

const timeline = (host: HTMLElement) => host.querySelector('[data-testid="step-timeline"]');

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('Run', () => {
  it('renders the step timeline, input and the wait', async () => {
    const view = await mount(<Run {...props()} />);
    const rows = timeline(view.host)?.querySelectorAll('tbody tr') ?? [];
    expect(rows).toHaveLength(2);
    expect(rows[0]?.textContent).toContain('prepare');
    expect(rows[0]?.textContent).toContain('Step');
    expect(rows[0]?.textContent).toContain('1000 ms');
    expect(rows[1]?.textContent).toContain('Wait');
    expect(view.host.textContent).toContain('"order": 17');
    expect(view.host.querySelector('[data-testid="waits-panel"]')?.textContent).toContain(
      'Role admin',
    );
    view.unmount();
  });

  it('links the workflow to the definitions page', async () => {
    const view = await mount(<Run {...props()} />);
    const link = view.host.querySelector('a[href="/admin/workflows/definitions"]');
    expect(link?.textContent).toContain('demo.approval');
    view.unmount();
  });

  it('says "No deadline" for a wait whose token never expires', async () => {
    const base = props();
    const waits = base.waits.map((wait) => ({ ...wait, expires_at: null }));
    const view = await mount(<Run {...props({ waits })} />);
    const panel = view.host.querySelector('[data-testid="waits-panel"]')?.textContent ?? '';
    expect(panel).toContain('No deadline');
    expect(panel).not.toContain('Expires');
    view.unmount();
  });

  it('labels a known error code', async () => {
    const view = await mount(
      <Run {...props({}, { status: 'failed', error: { code: 'replay_mismatch', seq: 2 } })} />,
    );
    expect(view.host.textContent).toContain('Replay did not match the recorded steps');
    view.unmount();
  });

  it('hides the manage actions without can.manage', async () => {
    const view = await mount(<Run {...props({ can: { manage: false, resume: {} } })} />);
    expect(button('Cancel run', view.host)).toBeNull();
    expect(button('Replay from here', view.host)).toBeNull();
    expect(button('Approve', view.host)).toBeNull();
    view.unmount();
  });

  it('offers retry only for a failed run', async () => {
    const waiting = await mount(<Run {...props()} />);
    expect(button('Retry run', waiting.host)).toBeNull();
    expect(button('Cancel run', waiting.host)).not.toBeNull();
    waiting.unmount();
    const failed = await mount(<Run {...props({}, { status: 'failed' })} />);
    expect(button('Retry run', failed.host)).not.toBeNull();
    expect(button('Cancel run', failed.host)).toBeNull();
    failed.unmount();
  });

  it('cancels and reloads', async () => {
    const calls = stubFetch({ [`POST ${BASE}/cancel`]: [200, { ok: true, status: 'cancelled' }] });
    const view = await mount(<Run {...props()} />);
    await click(button('Cancel run', view.host));
    await flush();
    expect(calls.map((c) => c.url)).toEqual([`${BASE}/cancel`]);
    expect(router.reload).toHaveBeenCalled();
    view.unmount();
  });

  it('asks before replaying, then posts the seq and reloads', async () => {
    const calls = stubFetch({ [`POST ${BASE}/replay`]: [200, { ok: true, status: 'pending' }] });
    const view = await mount(<Run {...props()} />);
    const rows = timeline(view.host)?.querySelectorAll('tbody tr') ?? [];
    await click(button('Replay from here', rows[1] as HTMLElement));
    expect(calls).toHaveLength(0);
    expect(document.body.textContent).toContain('Replay from step 1?');
    await click(button('Replay'));
    await flush();
    expect(calls).toEqual([{ url: `${BASE}/replay`, method: 'POST', body: { seq: 1 } }]);
    expect(router.reload).toHaveBeenCalled();
    view.unmount();
  });

  it('shows a conflict inline and refreshes', async () => {
    stubFetch({ [`POST ${BASE}/cancel`]: [409, { detail: 'not applicable' }] });
    const view = await mount(<Run {...props()} />);
    await click(button('Cancel run', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain(
      'no longer in a state this action applies to',
    );
    expect(router.reload).toHaveBeenCalled();
    view.unmount();
  });

  it('approves a wait with a note and reloads', async () => {
    const calls = stubFetch({
      [`POST ${BASE}/waits/approval/resume`]: [200, { result: 'delivered' }],
    });
    const view = await mount(<Run {...props()} />);
    const note = view.host.querySelector('textarea');
    if (!note) throw new Error('no note field');
    await setValue(note, 'looks good');
    await click(button('Approve', view.host));
    await flush();
    expect(calls).toEqual([
      {
        url: `${BASE}/waits/approval/resume`,
        method: 'POST',
        body: { approved: true, note: 'looks good' },
      },
    ]);
    expect(router.reload).toHaveBeenCalled();
    view.unmount();
  });

  it('rejects a wait and reports a missing wait', async () => {
    const calls = stubFetch({
      [`POST ${BASE}/waits/approval/resume`]: [200, { result: 'not_found' }],
    });
    const view = await mount(<Run {...props()} />);
    await click(button('Reject', view.host));
    await flush();
    expect(calls[0]?.body).toEqual({ approved: false });
    expect(view.host.querySelector('[role="alert"]')?.textContent).toBe(
      'This wait is no longer open: it was answered, it expired, or the run ended.',
    );
    view.unmount();
  });

  it('hides the approve form when the viewer may not resume', async () => {
    const view = await mount(
      <Run {...props({ can: { manage: true, resume: { approval: false } } })} />,
    );
    expect(button('Approve', view.host)).toBeNull();
    expect(view.host.querySelector('textarea')).toBeNull();
    view.unmount();
  });
});

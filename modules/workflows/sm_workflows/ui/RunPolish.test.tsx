// @vitest-environment happy-dom
import { act, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BASE, props } from './run-fixtures';
import type { RunProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({
  AdminLayout: ({ children }: { children: unknown }) => children,
}));

const { button, click, flush, mount, setValue, stubFetch } = await import('./page-test-support');
const { default: Run } = await import('../pages/Run');

const flipper = { to: (_status: RunProps['run']['status']) => {} };

function Harness() {
  const [status, setStatus] = useState<RunProps['run']['status']>('waiting');
  flipper.to = setStatus;
  return <Run {...props({}, { status })} />;
}

const timeline = (host: HTMLElement) => host.querySelector('[data-testid="step-timeline"]');

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('Run polish', () => {
  it('shows the initiator name and the user name on a wait instead of their ids', async () => {
    const base = props({}, { initiator_name: 'Ada Lovelace' });
    const waits = base.waits.map((w) => ({ ...w, user_id: 'u-9', user_name: 'Grace Hopper' }));
    const view = await mount(<Run {...props({ waits }, { initiator_name: 'Ada Lovelace' })} />);
    expect(view.host.textContent).toContain('Ada Lovelace');
    expect(view.host.textContent).not.toContain('u-1');
    expect(view.host.querySelector('[data-testid="waits-panel"]')?.textContent).toContain(
      'User Grace Hopper',
    );
    view.unmount();
  });

  it('shows a waiting step and its open wait as Closed once the run is cancelled', async () => {
    const view = await mount(<Run {...props({}, { status: 'cancelled' })} />);
    const rows = timeline(view.host)?.querySelectorAll('tbody tr') ?? [];
    expect(rows[1]?.textContent).toContain('Closed');
    expect(rows[1]?.textContent).not.toContain('Waiting');
    const panel = view.host.querySelector('[data-testid="waits-panel"]')?.textContent ?? '';
    expect(panel).toContain('Closed');
    expect(panel).not.toContain('Open');
    view.unmount();
  });

  it('shows Closed, not Expired, for a wait the cancel expired', async () => {
    const base = props({}, { status: 'cancelled' });
    const waits = base.waits.map((w) => ({ ...w, expired: true }));
    const view = await mount(<Run {...base} waits={waits} />);
    const panel = view.host.querySelector('[data-testid="waits-panel"]')?.textContent ?? '';
    expect(panel).toContain('Closed');
    expect(panel).not.toContain('Expired');
    expect(panel).not.toContain('Expires');
    view.unmount();
  });

  it('keeps Waiting and Open on an active run', async () => {
    const view = await mount(<Run {...props()} />);
    const rows = timeline(view.host)?.querySelectorAll('tbody tr') ?? [];
    expect(rows[1]?.textContent).toContain('Waiting');
    expect(view.host.querySelector('[data-testid="waits-panel"]')?.textContent).toContain('Open');
    view.unmount();
  });

  it('truncates the step output in a titled cell', async () => {
    const view = await mount(<Run {...props()} />);
    const cell = timeline(view.host)?.querySelector('tbody tr td div.max-w-xs.truncate');
    expect(cell?.getAttribute('title')).toContain('prepared');
    view.unmount();
  });

  it('lets a long step error wrap instead of clipping it', async () => {
    const base = props({}, { status: 'failed' });
    const long = 'boom '.repeat(150);
    const steps = base.steps.map((s, i) =>
      i === 0 ? { ...s, status: 'failed' as const, error: long } : s,
    );
    const view = await mount(<Run {...base} steps={steps} />);
    const cell = timeline(view.host)?.querySelector(
      'tbody tr td div.whitespace-normal.break-words',
    );
    expect(cell?.textContent).toBe(long);
    expect(cell?.classList.contains('truncate')).toBe(false);
    view.unmount();
  });

  it('counts the note and words a 422 as too long', async () => {
    stubFetch({ [`POST ${BASE}/waits/approval/resume`]: [422, { detail: 'too long' }] });
    const view = await mount(<Run {...props()} />);
    expect(view.host.textContent).toContain('0 / 2000');
    expect(view.host.querySelector('textarea')?.getAttribute('maxlength')).toBe('2000');
    const note = view.host.querySelector('textarea');
    if (!note) throw new Error('no note field');
    await setValue(note, 'abc');
    expect(view.host.textContent).toContain('3 / 2000');
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toBe(
      'The note is too long (at most 2000 characters).',
    );
    view.unmount();
  });

  it('words a 422 on retry as a failed action, not a long note', async () => {
    stubFetch({ [`POST ${BASE}/retry`]: [422, { detail: 'bad' }] });
    const view = await mount(<Run {...props({}, { status: 'failed' })} />);
    await click(button('Retry run', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toBe(
      'The action failed. Try again.',
    );
    view.unmount();
  });

  it('drops the delivered notice once the run status changes', async () => {
    stubFetch({ [`POST ${BASE}/waits/approval/resume`]: [200, { result: 'delivered' }] });
    const view = await mount(<Harness />);
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.textContent).toContain('Your answer was delivered.');
    await act(async () => flipper.to('completed'));
    expect(view.host.textContent).not.toContain('Your answer was delivered.');
    view.unmount();
  });
});

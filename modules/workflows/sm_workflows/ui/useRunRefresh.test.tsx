// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RunDetail, StepRow, WaitRow } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());

const { mount, router } = await import('./page-test-support');
const { REFRESH_MS, isMoving, useRunRefresh } = await import('./hooks/useRunRefresh');

const run = (status: RunDetail['status']) => ({ status }) as RunDetail;
const step = (name: string, status: StepRow['status']) => ({ name, status }) as StepRow;
const wait = (name: string, consumed: boolean) =>
  ({ name, consumed_at: consumed ? '2026-12-04T10:00:00+00:00' : null }) as WaitRow;

describe('isMoving', () => {
  it('follows pending and running runs', () => {
    expect(isMoving(run('pending'), [], [])).toBe(true);
    expect(isMoving(run('running'), [], [])).toBe(true);
  });

  it('follows a waiting run only while an answer awaits its wait step', () => {
    const open = [step('approval', 'waiting')];
    expect(isMoving(run('waiting'), open, [wait('approval', true)])).toBe(true);
    expect(isMoving(run('waiting'), open, [wait('approval', false)])).toBe(false);
    // An earlier wait answered and settled; the run now waits on another.
    const later = [step('first', 'completed'), step('second', 'waiting')];
    expect(isMoving(run('waiting'), later, [wait('first', true), wait('second', false)])).toBe(
      false,
    );
  });

  it('gives up on a stuck run', () => {
    expect(isMoving({ status: 'running', stuck: true } as RunDetail, [], [])).toBe(false);
  });

  it('leaves settled and parked runs alone', () => {
    for (const status of ['sleeping', 'completed', 'failed', 'cancelled'] as const) {
      expect(isMoving(run(status), [], [wait('approval', true)])).toBe(false);
    }
  });
});

function Probe({ status }: { status: RunDetail['status'] }) {
  useRunRefresh(run(status), [], []);
  return null;
}

describe('useRunRefresh', () => {
  afterEach(() => {
    vi.useRealTimers();
    router.reload.mockReset();
    document.body.innerHTML = '';
  });

  it('reloads the run props, one reload at a time, while the run moves', async () => {
    vi.useFakeTimers();
    let finish = () => {};
    router.reload.mockImplementation((options: { onFinish: () => void }) => {
      finish = options.onFinish;
    });
    await mount(<Probe status="running" />);
    vi.advanceTimersByTime(REFRESH_MS * 3);
    expect(router.reload).toHaveBeenCalledTimes(1); // the first has not finished yet
    expect(router.reload).toHaveBeenCalledWith(
      expect.objectContaining({ only: ['run', 'steps', 'waits', 'can'] }),
    );
    finish();
    vi.advanceTimersByTime(REFRESH_MS);
    expect(router.reload).toHaveBeenCalledTimes(2);
  });

  it('skips a hidden tab', async () => {
    vi.useFakeTimers();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    await mount(<Probe status="running" />);
    vi.advanceTimersByTime(REFRESH_MS * 3);
    expect(router.reload).not.toHaveBeenCalled();
    hidden.mockRestore();
  });

  it('does not reload a settled run', async () => {
    vi.useFakeTimers();
    await mount(<Probe status="completed" />);
    vi.advanceTimersByTime(REFRESH_MS * 3);
    expect(router.reload).not.toHaveBeenCalled();
  });
});

// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RunDetail, StepRow, WaitRow } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());

const { mount, router } = await import('./page-test-support');
const {
  REFRESH_MS,
  SLEEP_FOLLOW_MS,
  SLEEP_REFRESH_MS,
  WAIT_REFRESH_MS,
  isMoving,
  nextDelay,
  useRunRefresh,
} = await import('./hooks/useRunRefresh');

const run = (status: RunDetail['status']) => ({ status }) as RunDetail;
const step = (name: string, status: StepRow['status']) => ({ name, status }) as StepRow;
const wait = (name: string, consumed: boolean) =>
  ({ name, consumed_at: consumed ? '2026-12-04T10:00:00+00:00' : null }) as WaitRow;

describe('isMoving', () => {
  it('follows pending and running runs', () => {
    expect(isMoving(run('pending'), [], [])).toBe(true);
    expect(isMoving(run('running'), [], [])).toBe(true);
  });

  it('always follows a waiting run (someone may answer at any time)', () => {
    const open = [step('approval', 'waiting')];
    expect(isMoving(run('waiting'), open, [wait('approval', true)])).toBe(true);
    expect(isMoving(run('waiting'), open, [wait('approval', false)])).toBe(true);
    expect(isMoving({ status: 'waiting', stuck: true } as RunDetail, open, [])).toBe(false);
  });

  it('gives up on a stuck run', () => {
    expect(isMoving({ status: 'running', stuck: true } as RunDetail, [], [])).toBe(false);
  });

  it('leaves settled runs alone', () => {
    for (const status of ['completed', 'failed', 'cancelled'] as const) {
      expect(isMoving(run(status), [], [wait('approval', true)])).toBe(false);
    }
  });

  it('follows a sleeping run only when it wakes soon or is due', () => {
    const now = Date.parse('2026-12-05T12:00:00Z');
    const asleep = (ms: number) =>
      ({ status: 'sleeping', wake_at: new Date(now + ms).toISOString() }) as RunDetail;
    expect(isMoving(asleep(5_000), [], [], now)).toBe(true);
    expect(isMoving(asleep(-60_000), [], [], now)).toBe(true); // due; the sweep wakes it
    expect(isMoving(asleep(SLEEP_FOLLOW_MS), [], [], now)).toBe(true);
    expect(isMoving(asleep(SLEEP_FOLLOW_MS + 1), [], [], now)).toBe(false);
    expect(isMoving({ status: 'sleeping', wake_at: null } as RunDetail, [], [], now)).toBe(false);
  });
});

describe('nextDelay', () => {
  const now = Date.parse('2026-12-05T12:00:00Z');
  const asleep = (ms: number) =>
    ({ status: 'sleeping', wake_at: new Date(now + ms).toISOString() }) as RunDetail;

  it('checks a moving run every REFRESH_MS', () => {
    expect(nextDelay(run('running'), [], [], now)).toBe(REFRESH_MS);
  });

  it('checks a waiting run every WAIT_REFRESH_MS, fast while an answer awaits its step', () => {
    const open = [step('approval', 'waiting')];
    expect(nextDelay(run('waiting'), open, [wait('approval', false)], now)).toBe(WAIT_REFRESH_MS);
    expect(nextDelay(run('waiting'), open, [], now)).toBe(WAIT_REFRESH_MS);
    expect(nextDelay(run('waiting'), open, [wait('approval', true)], now)).toBe(REFRESH_MS);
  });

  it('checks a sleeping run when it is due, and no more often than SLEEP_REFRESH_MS', () => {
    expect(nextDelay(asleep(60_000), [], [], now)).toBe(60_000);
    expect(nextDelay(asleep(1_000), [], [], now)).toBe(SLEEP_REFRESH_MS);
    expect(nextDelay(asleep(-30_000), [], [], now)).toBe(SLEEP_REFRESH_MS);
  });
});

function Probe({ status, wakeAt = null }: { status: RunDetail['status']; wakeAt?: string | null }) {
  useRunRefresh({ status, wake_at: wakeAt } as RunDetail, [], []);
  return null;
}

const flip = { turn: () => {} };

/** A sleeping run with a long sleep left that turns pending, as after a replay. */
function Flip() {
  const [pending, setPending] = React.useState(false);
  flip.turn = () => setPending(true);
  return pending ? (
    <Probe status="pending" />
  ) : (
    <Probe status="sleeping" wakeAt="2026-12-05T12:08:00+00:00" />
  );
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

  it('reloads a sleeping run once it is due, then every SLEEP_REFRESH_MS', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse('2026-12-05T12:00:00Z'));
    router.reload.mockImplementation((options: { onFinish: () => void }) => options.onFinish());
    await mount(<Probe status="sleeping" wakeAt="2026-12-05T12:00:20+00:00" />);
    vi.advanceTimersByTime(19_000);
    expect(router.reload).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1_000);
    expect(router.reload).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(SLEEP_REFRESH_MS);
    expect(router.reload).toHaveBeenCalledTimes(2);
  });

  it('re-times a pending long sleep when the run turns pending (replay)', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse('2026-12-05T12:00:00Z'));
    await mount(<Flip />);
    await act(async () => flip.turn());
    vi.advanceTimersByTime(REFRESH_MS);
    expect(router.reload).toHaveBeenCalledTimes(1);
  });

  it('leaves a long sleep and an unreadable wake_at alone', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse('2026-12-05T12:00:00Z'));
    await mount(<Probe status="sleeping" wakeAt="2026-12-05T13:00:00+00:00" />);
    await mount(<Probe status="sleeping" wakeAt="not a date" />);
    vi.advanceTimersByTime(SLEEP_FOLLOW_MS * 2);
    expect(router.reload).not.toHaveBeenCalled();
  });

  it('does not reload a settled run', async () => {
    vi.useFakeTimers();
    await mount(<Probe status="completed" />);
    await mount(<Probe status="cancelled" />);
    vi.advanceTimersByTime(WAIT_REFRESH_MS * 3);
    expect(router.reload).not.toHaveBeenCalled();
  });

  it('polls a waiting run without an answer every 15 s', async () => {
    vi.useFakeTimers();
    router.reload.mockImplementation((options: { onFinish: () => void }) => options.onFinish());
    await mount(<Probe status="waiting" />);
    vi.advanceTimersByTime(WAIT_REFRESH_MS - 1);
    expect(router.reload).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(router.reload).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(WAIT_REFRESH_MS);
    expect(router.reload).toHaveBeenCalledTimes(2);
  });
});

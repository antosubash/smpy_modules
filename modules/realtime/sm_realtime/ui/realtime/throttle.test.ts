import { Window } from 'happy-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { createThrottle } from './throttle';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('throttle_merges_only_leading_trailing', () => {
  vi.useFakeTimers();
  const flush = vi.fn();
  const throttle = createThrottle(1000, flush, () => false);
  throttle.queue(['a', 'a']);
  throttle.queue(['b']);
  throttle.queue(['b', 'c']);
  expect(flush.mock.calls).toEqual([[['a']]]);
  vi.advanceTimersByTime(1000);
  expect(flush.mock.calls).toEqual([[['a']], [['b', 'c']]]);
  vi.advanceTimersByTime(1000);
  expect(flush).toHaveBeenCalledTimes(2);
  throttle.dispose();
});

it('hidden_tab_buffers_then_flushes_once', () => {
  vi.useFakeTimers();
  const window = new Window();
  vi.stubGlobal('document', window.document);
  let hidden = true;
  const flush = vi.fn();
  const throttle = createThrottle(1000, flush, () => hidden);
  throttle.queue(['a', 'b']);
  throttle.queue(['b', 'c']);
  vi.advanceTimersByTime(2000);
  expect(flush).not.toHaveBeenCalled();
  hidden = false;
  window.document.dispatchEvent(new window.Event('visibilitychange'));
  window.document.dispatchEvent(new window.Event('visibilitychange'));
  vi.advanceTimersByTime(2000);
  expect(flush.mock.calls).toEqual([[['a', 'b', 'c']]]);
  throttle.dispose();
});

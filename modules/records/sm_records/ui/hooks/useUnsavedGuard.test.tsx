// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { act, mount } from '../page-tests/test-dom';

type BeforeEvent = {
  detail: { visit: { only: string[] } };
  preventDefault: () => void;
};

let beforeHandler: ((event: BeforeEvent) => void) | null = null;
const offBefore = vi.fn();

vi.mock('@inertiajs/react', () => ({
  router: {
    on: vi.fn((event: string, cb: (e: BeforeEvent) => void) => {
      if (event === 'before') beforeHandler = cb;
      return offBefore;
    }),
  },
}));

const { useUnsavedGuard } = await import('./useUnsavedGuard');

type Guard = ReturnType<typeof useUnsavedGuard>;

function Probe({ dirty, onRender }: { dirty: boolean; onRender: (guard: Guard) => void }) {
  onRender(useUnsavedGuard(dirty));
  return null;
}

function fireBefore(only: string[] = []) {
  const preventDefault = vi.fn();
  beforeHandler?.({ detail: { visit: { only } }, preventDefault });
  return preventDefault;
}

function fireBeforeUnload() {
  const event = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent;
  window.dispatchEvent(event);
  return event;
}

describe('useUnsavedGuard', () => {
  const originalConfirm = window.confirm;
  let confirm: ReturnType<typeof vi.fn<typeof window.confirm>>;

  beforeEach(() => {
    beforeHandler = null;
    offBefore.mockClear();
    confirm = vi.fn<typeof window.confirm>(() => false);
    window.confirm = confirm;
  });

  afterEach(() => {
    window.confirm = originalConfirm;
  });

  it('allows Inertia navigation and unload without prompting when clean', async () => {
    const view = await mount(<Probe dirty={false} onRender={() => {}} />);

    expect(fireBefore()).not.toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
    expect(fireBeforeUnload().defaultPrevented).toBe(false);

    await view.unmount();
    expect(offBefore).toHaveBeenCalledTimes(1);
  });

  it('cancels navigation when the user declines and permits it when accepted', async () => {
    confirm.mockReturnValueOnce(false).mockReturnValueOnce(true);
    const view = await mount(<Probe dirty onRender={() => {}} />);

    expect(fireBefore()).toHaveBeenCalledTimes(1);
    expect(fireBefore()).not.toHaveBeenCalled();
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(fireBeforeUnload().defaultPrevented).toBe(true);

    await view.unmount();
  });

  it('skips confirmation for partial reloads and after allow() is called', async () => {
    let guard!: Guard;
    const view = await mount(
      <Probe
        dirty
        onRender={(next) => {
          guard = next;
        }}
      />,
    );

    expect(fireBefore(['items'])).not.toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();

    await act(async () => {
      guard.allow();
    });
    expect(fireBefore()).not.toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
    expect(fireBeforeUnload().defaultPrevented).toBe(false);

    await view.unmount();
  });
});
